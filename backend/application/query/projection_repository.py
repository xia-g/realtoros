"""D1.3 — ProjectionRepository (read-only) для Universal Search.

Репозиторий — единственное место, где строится SQL (B4 конвенция,
D1.1 §4.4): ``Route → ApplicationService → UniversalSearchService →
ProjectionRepository``. Роуты raw SQL не содержат (Freeze v4, B4).

Контракт:

.. code-block:: python

    repo = DealProjectionRepository(session)
    result: SearchResult[SearchItem] = await repo.search(request)

``search`` использует FilterSet/SortSpec из D1.2 (``build_specs`` /
``resolve_sort``) поверх whitelist-колонок проекции (D1.3 projections).
Всегда COUNT + SELECT, без N+1; агрегаты 1:N (участники, checkpoints,
SLA) догружаются ОДНИМ батч-запросом на страницу (``_enrich``).

**Read-only (I15):** репозиторий никогда не вызывает ``commit`` /
``flush`` / ``add`` — только ``execute(SELECT ...)``.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, ClassVar
from uuid import UUID

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.application.query.models import (
    EntityType,
    SearchItem,
    SearchRequest,
    SearchResult,
)
from backend.application.query.projections import (
    DealProjection,
    DocumentProjection,
    OrganizationProjection,
    Projection,
    WorkflowProjection,
)
from backend.application.query.specifications import build_specs, resolve_sort
from backend.models.client import Client
from backend.models.deal_checkpoint import DealCheckpoint
from backend.models.deal_participant import DealParticipant
from backend.models.deal_sla import DealSLA

# Тип колонки-whitelist'а: имя поля сущности → SQLAlchemy-колонка.
ColumnMap = dict[str, Any]


class ProjectionRepository(ABC):
    """Read-only репозиторий проекции.

    Подклассы фиксируют ``projection`` (D1.3 read projection) и опционально
    переопределяют ``_enrich`` для батч-догрузки 1:N агрегатов.
    """

    projection: ClassVar[type[Projection]]

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ── Публичный контракт ─────────────────────────────────────────

    async def search(self, request: SearchRequest) -> SearchResult[SearchItem]:
        """Выполнить поиск по проекции: COUNT + SELECT, без commit (I15).

        - ``filters`` + ``q`` → спецификации (D1.2 ``build_specs``),
          whitelist-поля проекции; неизвестное поле → 422;
        - ``sort`` → ``resolve_sort`` (whitelist + id tie-break, P8);
        - ``page`` → limit/offset (B4, Freeze v4 §4.2).
        """
        stmt = self._apply_specs(request)
        total = await self._count(stmt)

        order_by = resolve_sort(
            request.sort,
            self.projection.columns,
            self.projection.id_column,
            self.projection.sort_contract,
        )
        stmt = stmt.order_by(
            *[col.desc() if descending else col.asc() for col, descending in order_by]
        )
        stmt = stmt.limit(request.page.limit).offset(request.page.offset)

        result = await self._session.execute(stmt)
        rows = result.all()
        items = [self.projection.to_item(row) for row in rows]
        await self._enrich(items, rows)
        return SearchResult(
            items=items,
            total=total,
            limit=request.page.limit,
            offset=request.page.offset,
        )

    # ── Построение запроса ─────────────────────────────────────────

    def _apply_specs(self, request: SearchRequest) -> Select:
        """Базовый SELECT + default-спецификации + фильтры/поиск (D1.2)."""
        stmt = self.projection.base_stmt()
        for spec in self.projection.default_specs():
            stmt = spec.apply(stmt)
        for spec in build_specs(
            request,
            self.projection.resolver,
            self.projection.search_fields,
        ):
            stmt = spec.apply(stmt)
        for spec in self.projection.extra_specs(request):
            stmt = spec.apply(stmt)
        return stmt

    async def _count(self, stmt: Select) -> int:
        """COUNT полного числа совпадений ДО среза (один запрос, D1.1 §2.4)."""
        count_stmt = select(func.count()).select_from(stmt.subquery())
        return (await self._session.execute(count_stmt)).scalar_one()

    # ── Батч-догрузка 1:N агрегатов (не N+1) ───────────────────────

    async def _enrich(self, items: list[SearchItem], rows: list[Any]) -> None:
        """Hook: один батч-запрос на страницу для 1:N данных агрегата."""
        return None


class DealProjectionRepository(ProjectionRepository):
    """DealProjection: participants догружаются батч-запросом по deal_id."""

    projection = DealProjection

    async def _enrich(self, items: list[SearchItem], rows: list[Any]) -> None:
        deal_ids = [UUID(str(row.id)) for row in rows]
        if not deal_ids:
            return
        result = await self._session.execute(
            select(
                DealParticipant.deal_id.label("deal_id"),
                Client.full_name.label("full_name"),
                DealParticipant.role.label("role"),
            )
            .join(Client, Client.id == DealParticipant.client_id)
            .where(
                DealParticipant.deal_id.in_(deal_ids),
                DealParticipant.deleted_at.is_(None),
            )
            .order_by(DealParticipant.created_at)
        )
        by_deal: dict[UUID, list[dict[str, Any]]] = {}
        for row in result.all():
            by_deal.setdefault(row.deal_id, []).append(
                {"full_name": row.full_name, "role": row.role}
            )
        for item in items:
            item.data["participants"] = by_deal.get(UUID(str(item.entity_id)), [])


class DocumentProjectionRepository(ProjectionRepository):
    """DocumentProjection: 1:1 JOIN в базовом SELECT, enrich не нужен."""

    projection = DocumentProjection


class OrganizationProjectionRepository(ProjectionRepository):
    """OrganizationProjection: 1:1 таблица, enrich не нужен."""

    projection = OrganizationProjection


class WorkflowProjectionRepository(ProjectionRepository):
    """WorkflowProjection: checkpoints + SLA догружаются батч-запросом."""

    projection = WorkflowProjection

    async def _enrich(self, items: list[SearchItem], rows: list[Any]) -> None:
        deal_ids = [UUID(str(row.deal_id)) for row in rows]
        if not deal_ids:
            return

        # Сводка checkpoints: всего / выполнено (один GROUP BY-запрос).
        cp_result = await self._session.execute(
            select(
                DealCheckpoint.deal_id.label("deal_id"),
                func.count().label("total"),
                func.count().filter(DealCheckpoint.is_completed.is_(True)).label("completed"),
            )
            .where(DealCheckpoint.deal_id.in_(deal_ids))
            .group_by(DealCheckpoint.deal_id)
        )
        cp_by_deal: dict[UUID, dict[str, int]] = {}
        for row in cp_result.all():
            cp_by_deal[row.deal_id] = {"total": row.total, "completed": row.completed}

        # Ближайший SLA (MIN due_date) + его статус (один запрос).
        sla_result = await self._session.execute(
            select(
                DealSLA.deal_id.label("deal_id"),
                DealSLA.due_date.label("due_date"),
                DealSLA.status.label("status"),
            )
            .where(DealSLA.deal_id.in_(deal_ids))
            .order_by(DealSLA.due_date, DealSLA.created_at)
        )
        sla_by_deal: dict[UUID, dict[str, Any]] = {}
        for row in sla_result.all():
            sla_by_deal.setdefault(
                row.deal_id,
                {"due_date": _iso(row.due_date), "status": row.status},
            )

        for item in items:
            deal_id = UUID(str(item.data["deal_id"]))
            item.data["checkpoints"] = cp_by_deal.get(deal_id, {"total": 0, "completed": 0})
            item.data["sla"] = sla_by_deal.get(deal_id)


def _iso(value: Any) -> str | None:
    """date/datetime → ISO-строка; None → None."""
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)
