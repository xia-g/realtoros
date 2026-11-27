"""D1.3 — Read projections (read-side представления).

Определяет, **что именно читает** query-слой D1 (D1.1 §3): read-only
проекции для 4 агрегатов поверх существующих таблиц Freeze v4:

- ``DealProjection`` — ``deals`` + ``deal_participants`` + контекст
  ``properties`` + ``compliance.organization_profiles`` (JOIN-карта §3.3);
- ``DocumentProjection`` — ``public.document_intake`` (canonical, I3) +
  ``documents`` (read-проекция, LEFT JOIN по document identity);
- ``OrganizationProjection`` — ``compliance.organization_profiles``;
- ``WorkflowProjection`` — ``deal_workflows`` + ``deals`` (org-scope/title);
  checkpoints/SLA агрегируются батч-запросом (не N+1).

Каждая проекция = класс с:
- ``columns`` — whitelist полей (field name → ColumnElement) для фильтров и
  сортировки; неизвестное поле → 422 (``QueryValidationError``);
- ``search_fields`` — поля для текстового поиска q (ILIKE);
- ``default_specs`` — обязательные фильтры (NotDeleted / NotArchived);
- ``base_stmt()`` — SELECT только с разрешёнными JOIN (D1.1 §3.3);
- ``to_item(row)`` — сериализация строки в ``SearchItem`` (агрегат §3.2).

**Запрещено (D1.1 §3.3):** JOIN к ``graph_nodes``/``graph_edges``,
``event_outbox``, любые записывающие операции. Read-only (I15): модуль
только строит SELECT, ничего не пишет.

**Важно:** ``public.document_intake`` не имеет ORM-модели (read через raw
SQL в legacy-коде) — здесь определяется read-only ``Table`` на локальном
``MetaData()`` (не ``Base.metadata``), поэтому Alembic его не видит и
миграции не затрагиваются (write-side не трогаем).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, ClassVar
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    Integer,
    MetaData,
    Select,
    String,
    Table,
    Uuid,
    func,
    literal,
    select,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.sql.elements import ColumnElement

from backend.application.query.errors import QueryValidationError
from backend.application.query.models import (
    SORT_CONTRACTS,
    EntityType,
    SearchItem,
    SortContract,
)
from backend.application.query.specifications import QuerySpecification
from backend.compliance.infrastructure.persistence.tables import OrganizationProfileTable
from backend.models.client import Client
from backend.models.deal import Deal
from backend.models.deal_checkpoint import DealCheckpoint
from backend.models.deal_participant import DealParticipant
from backend.models.deal_sla import DealSLA
from backend.models.deal_workflow import DealWorkflow
from backend.models.document import Document
from backend.models.property import Property

# ═══════════════════════════════════════════════════════════════════
# Read-only Table для public.document_intake (canonical, I3)
# Локальный MetaData — НЕ Base.metadata: Alembic не видит, write-side цел.
# ═══════════════════════════════════════════════════════════════════

_document_intake_meta = MetaData()

document_intake = Table(
    "document_intake",
    _document_intake_meta,
    Column("document_id", String, primary_key=True),
    Column("organization_id", String, nullable=True),
    Column("uploaded_by", String, nullable=True),
    Column("uploaded_at", DateTime(timezone=True), nullable=True),
    Column("status", String, nullable=True),
    Column("pipeline_stage", String, nullable=True),
    Column("storage_uri", String, nullable=True),
    Column("mime_type", String, nullable=True),
    Column("page_count", Integer, nullable=True),
    Column("size_bytes", BigInteger, nullable=True),
    Column("checksum", String, nullable=True),
    Column("original_filename", String, nullable=True),
    Column("metadata", JSONB, nullable=True),
    Column("profile", JSONB, nullable=True),
    Column("promoted_deal_id", Uuid, nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=True),
    Column("updated_at", DateTime(timezone=True), nullable=True),
    schema="public",
)

# ═══════════════════════════════════════════════════════════════════
# Базовые спецификации (read-only)
# ═══════════════════════════════════════════════════════════════════


class NotDeletedSpec(QuerySpecification):
    """``deleted_at IS NULL`` — как B4 NotDeletedSpec."""

    def __init__(self, column: ColumnElement[Any]) -> None:
        self._column = column

    def apply(self, stmt: Select) -> Select:
        return stmt.where(self._column.is_(None))


class NotArchivedSpec(QuerySpecification):
    """``archived_at IS NULL`` — soft-delete для compliance.organization_profiles."""

    def __init__(self, column: ColumnElement[Any]) -> None:
        self._column = column

    def apply(self, stmt: Select) -> Select:
        return stmt.where(self._column.is_(None))


class ParticipantNameSpec(QuerySpecification):
    """Поиск сделок по ФИО участника (D1.1 §3.1: «участники (ФИО, роль) для поиска»).

    Read-only EXISTS-подзапрос ``deal_participants ↔ clients`` — identity-цепочка
    участников (FK ``deal_participants.client_id → clients.id``), не обходит
    sole-writer'ов. Не умножает строки (в отличие от JOIN в основном SELECT),
    поэтому COUNT остаётся корректным.
    """

    def __init__(self, query: str) -> None:
        self._pattern = f"%{query.strip()}%"

    def apply(self, stmt: Select) -> Select:
        exists = (
            select(DealParticipant.id)
            .join(Client, Client.id == DealParticipant.client_id)
            .where(
                DealParticipant.deal_id == Deal.id,
                DealParticipant.deleted_at.is_(None),
                Client.full_name.ilike(self._pattern),
            )
            .exists()
        )
        return stmt.where(exists)


def sla_min_due_date() -> ColumnElement[Any]:
    """Scalar-подзапрос: MIN(due_date) из deal_slas для сделки workflow.

    Нужен для сортировки/фильтрации по ``due_date`` (D1.1 §2.4: Workflow sort
    ``due_date``) без JOIN к 1:N ``deal_slas`` (не умножает строки).
    """
    return (
        select(func.min(DealSLA.due_date))
        .where(DealSLA.deal_id == DealWorkflow.deal_id)
        .scalar_subquery()
    )


# ═══════════════════════════════════════════════════════════════════
# Проекции
# ═══════════════════════════════════════════════════════════════════


class Projection:
    """Базовый read-projection контракт (D1.3).

    Подклассы определяют whitelist-поля, базовый SELECT с разрешёнными JOIN
    и сериализацию агрегата. Никакого write-доступа (I15).
    """

    entity_type: ClassVar[EntityType]
    sort_contract: ClassVar[SortContract]
    columns: ClassVar[dict[str, ColumnElement[Any]]]
    search_fields: ClassVar[tuple[str, ...]] = ()
    id_column: ClassVar[ColumnElement[Any]]

    @classmethod
    def default_specs(cls) -> tuple[QuerySpecification, ...]:
        """Обязательные фильтры проекции (NotDeleted и т.п.)."""
        return ()

    @classmethod
    def base_stmt(cls) -> Select:
        """Базовый SELECT: только разрешённые JOIN (D1.1 §3.3)."""
        raise NotImplementedError

    @classmethod
    def extra_specs(cls, request: Any) -> list[QuerySpecification]:
        """Дополнительные спецификации поверх D1.2 build_specs (hook)."""
        return []

    @classmethod
    def to_item(cls, row: Any) -> SearchItem:
        """Сериализация строки SELECT → SearchItem (агрегат)."""
        raise NotImplementedError

    @classmethod
    def resolver(cls, field: str) -> ColumnElement[Any]:
        """Whitelist-резолвер поля → колонка; неизвестное поле → 422."""
        try:
            return cls.columns[field]
        except KeyError:
            raise QueryValidationError(
                f"Unknown filter field {field!r}",
                details={"field": field, "allowed": sorted(cls.columns)},
            ) from None


# ── Deal ───────────────────────────────────────────────────────────


class DealProjection(Projection):
    """DealAggregate: deal + участники + контекст property + организация.

    Разрешённые JOIN (D1.1 §3.3):
    - ``deals ↔ properties`` — адрес/контекст недвижимости (read-only);
    - ``deals ↔ compliance.organization_profiles`` — org-scope + название,
      через ``deals.organization_id`` (FK, миграция 044).

    Участники НЕ в основном SELECT (1:N умножил бы строки и COUNT) — они
    агрегируются батч-запросом в ``_enrich`` (репозиторий), не N+1.
    """

    entity_type = EntityType.DEAL
    sort_contract = SORT_CONTRACTS[EntityType.DEAL]
    id_column = Deal.id

    columns: dict[str, ColumnElement[Any]] = {
        "id": Deal.id,
        "title": Deal.deal_number.label("title"),
        "description": Deal.cancellation_reason.label("description"),
        "status": Deal.deal_stage.label("status"),
        "lifecycle_stage": Deal.deal_stage.label("lifecycle_stage"),
        "deal_type": Deal.deal_number.label("deal_type"),
        "price": Deal.transaction_price.label("price"),
        "source": Deal.cancellation_reason.label("source"),
        "organization_id": Deal.tenant_id.label("organization_id"),
        "property_id": Deal.property_id.label("property_id"),
        "created_at": Deal.created_at,
        "updated_at": Deal.updated_at,
    }

    search_fields: tuple[str, ...] = ("title", "description", "source")

    @classmethod
    def default_specs(cls) -> tuple[QuerySpecification, ...]:
        return (NotDeletedSpec(Deal.deleted_at),)

    @classmethod
    def base_stmt(cls) -> Select:
        return (
            select(
                Deal.id.label("id"),
                Deal.deal_number.label("title"),
                Deal.cancellation_reason.label("description"),
                Deal.deal_stage.label("status"),
                Deal.deal_stage.label("lifecycle_stage"),
                Deal.deal_number.label("deal_type"),
                Deal.transaction_price.label("price"),
                literal("RUB").label("price_currency"),
                Deal.cancellation_reason.label("source"),
                Deal.tenant_id.label("organization_id"),
                Deal.property_id.label("property_id"),
                Deal.created_at.label("created_at"),
                Deal.updated_at.label("updated_at"),
                Property.address_raw.label("property_address"),
                OrganizationProfileTable.name.label("organization_name"),
            )
            .outerjoin(Property, Property.id == Deal.property_id)
            .outerjoin(
                OrganizationProfileTable,
                OrganizationProfileTable.organization_id == Deal.tenant_id,
            )
        )

    @classmethod
    def extra_specs(cls, request: Any) -> list[QuerySpecification]:
        if request.q and request.q.strip():
            return [ParticipantNameSpec(request.q)]
        return []

    @classmethod
    def to_item(cls, row: Any) -> SearchItem:
        return SearchItem(
            entity_type=EntityType.DEAL,
            entity_id=str(row.id),
            title=row.title or "",
            data={
                "id": str(row.id),
                "title": row.title,
                "description": row.description,
                "status": row.status,
                "lifecycle_stage": row.lifecycle_stage,
                "deal_type": row.deal_type,
                "price": _num(row.price),
                "price_currency": row.price_currency,
                "source": row.source,
                "organization_id": _uuid(row.organization_id),
                "organization_name": row.organization_name,
                "property_address": row.property_address,
                "created_at": _iso(row.created_at),
                "updated_at": _iso(row.updated_at),
                "participants": [],  # наполняется _enrich (батч-запрос)
            },
        )


# ── Document ───────────────────────────────────────────────────────


class DocumentProjection(Projection):
    """DocumentAggregate: identity из document_intake + файловые метаданные + deal.

    Разрешённый JOIN (D1.1 §3.3): ``document_intake ↔ documents`` по document
    identity (I3); ``documents`` — read-проекция (файловые метаданные,
    ``deal_id``, ``document_type``). LEFT JOIN — intake-запись может не иметь
    строки в ``documents`` (promote-to-deal ещё не выполнен).

    Поисковые поля (D1.1 §1.1): contract_number, buyer/seller, profile,
    статус — из JSONB ``profile`` (frozen payload ``document.ready``).
    """

    entity_type = EntityType.DOCUMENT
    sort_contract = SORT_CONTRACTS[EntityType.DOCUMENT]
    id_column = document_intake.c.document_id

    # profile JSONB: contract_number, buyer_name, seller_name, total_price
    columns: dict[str, ColumnElement[Any]] = {
        "document_id": document_intake.c.document_id,
        "organization_id": document_intake.c.organization_id,
        "status": document_intake.c.status,
        "original_filename": document_intake.c.original_filename,
        "document_type": Document.document_type,
        "contract_number": document_intake.c.profile["contract_number"].astext,
        "buyer_name": document_intake.c.profile["buyer_name"].astext,
        "seller_name": document_intake.c.profile["seller_name"].astext,
        "total_price": document_intake.c.profile["total_price"].astext,
        "created_at": document_intake.c.created_at,
        "updated_at": document_intake.c.updated_at,
    }

    search_fields: tuple[str, ...] = (
        "original_filename",
        "contract_number",
        "buyer_name",
        "seller_name",
    )

    @classmethod
    def default_specs(cls) -> tuple[QuerySpecification, ...]:
        # document_intake не имеет deleted_at — обязательных фильтров нет.
        return ()

    @classmethod
    def base_stmt(cls) -> Select:
        return (
            select(
                document_intake.c.document_id.label("document_id"),
                document_intake.c.organization_id.label("organization_id"),
                document_intake.c.status.label("status"),
                document_intake.c.original_filename.label("original_filename"),
                document_intake.c.promoted_deal_id.label("promoted_deal_id"),
                document_intake.c.created_at.label("created_at"),
                document_intake.c.updated_at.label("updated_at"),
                Document.document_type.label("document_type"),
                Document.deal_id.label("deal_id"),
                Document.file_name.label("file_name"),
                Document.file_size.label("file_size"),
            )
            .select_from(document_intake)
            .outerjoin(
                Document,
                Document.id.cast(String) == document_intake.c.document_id,
            )
        )

    @classmethod
    def to_item(cls, row: Any) -> SearchItem:
        return SearchItem(
            entity_type=EntityType.DOCUMENT,
            entity_id=str(row.document_id),
            title=row.original_filename or str(row.document_id),
            data={
                "document_id": str(row.document_id),
                "organization_id": str(row.organization_id) if row.organization_id else None,
                "status": row.status,
                "document_type": row.document_type,
                "original_filename": row.original_filename,
                "file_name": row.file_name,
                "file_size": row.file_size,
                "deal_id": _uuid(row.deal_id),
                "promoted_deal_id": _uuid(row.promoted_deal_id),
                "created_at": _iso(row.created_at),
                "updated_at": _iso(row.updated_at),
            },
        )


# ── Organization ───────────────────────────────────────────────────


class OrganizationProjection(Projection):
    """OrganizationProfile: все профильные поля compliance.organization_profiles.

    Таблица — канонический источник Organization Domain (Freeze v4 §1).
    Soft-delete — ``archived_at`` (не ``deleted_at``): NotArchivedSpec.
    """

    entity_type = EntityType.ORGANIZATION
    sort_contract = SORT_CONTRACTS[EntityType.ORGANIZATION]
    id_column = OrganizationProfileTable.organization_id

    columns: dict[str, ColumnElement[Any]] = {
        "organization_id": OrganizationProfileTable.organization_id,
        "name": OrganizationProfileTable.name,
        "inn": OrganizationProfileTable.inn,
        "entity_type": OrganizationProfileTable.entity_type,
        "tax_regime": OrganizationProfileTable.tax_regime,
        "status": OrganizationProfileTable.status,
        "region_code": OrganizationProfileTable.region_code,
        "created_at": OrganizationProfileTable.created_at,
        "updated_at": OrganizationProfileTable.updated_at,
    }

    search_fields: tuple[str, ...] = ("name", "inn")

    @classmethod
    def default_specs(cls) -> tuple[QuerySpecification, ...]:
        return (NotArchivedSpec(OrganizationProfileTable.archived_at),)

    @classmethod
    def base_stmt(cls) -> Select:
        return select(
            OrganizationProfileTable.organization_id.label("organization_id"),
            OrganizationProfileTable.name.label("name"),
            OrganizationProfileTable.entity_type.label("entity_type"),
            OrganizationProfileTable.inn.label("inn"),
            OrganizationProfileTable.tax_regime.label("tax_regime"),
            OrganizationProfileTable.has_employees.label("has_employees"),
            OrganizationProfileTable.has_vat.label("has_vat"),
            OrganizationProfileTable.region_code.label("region_code"),
            OrganizationProfileTable.region_system.label("region_system"),
            OrganizationProfileTable.reporting_period.label("reporting_period"),
            OrganizationProfileTable.status.label("status"),
            OrganizationProfileTable.version.label("version"),
            OrganizationProfileTable.source.label("source"),
            OrganizationProfileTable.created_at.label("created_at"),
            OrganizationProfileTable.updated_at.label("updated_at"),
            OrganizationProfileTable.archived_at.label("archived_at"),
        )

    @classmethod
    def to_item(cls, row: Any) -> SearchItem:
        return SearchItem(
            entity_type=EntityType.ORGANIZATION,
            entity_id=str(row.organization_id),
            title=row.name or "",
            data={
                "organization_id": str(row.organization_id),
                "name": row.name,
                "entity_type": row.entity_type,
                "inn": row.inn,
                "tax_regime": row.tax_regime,
                "has_employees": bool(row.has_employees),
                "has_vat": bool(row.has_vat),
                "region_code": row.region_code,
                "region_system": row.region_system,
                "reporting_period": row.reporting_period,
                "status": row.status,
                "version": row.version,
                "source": row.source,
                "created_at": _iso(row.created_at),
                "updated_at": _iso(row.updated_at),
                "archived_at": _iso(row.archived_at) if row.archived_at else None,
            },
        )


# ── Workflow ───────────────────────────────────────────────────────


class WorkflowProjection(Projection):
    """WorkflowSummary: stage + checkpoints-сводка + SLA.

    Основная таблица — ``deal_workflows`` (1 строка = workflow сделки).
    Разрешённый JOIN (D1.1 §3.3): ``deal_workflows ↔ deals`` — org-scope
    (``deals.organization_id``) + заголовок сделки; read-only FK identity.

    Checkpoints и SLA — 1:N: в основном SELECT их НЕТ (умножили бы COUNT);
    сводки (всего/выполнено, due_date/status) агрегируются батч-запросом в
    ``_enrich`` (репозиторий). ``due_date`` для сортировки — scalar-подзапрос
    MIN(due_date) (``sla_min_due_date``).
    """

    entity_type = EntityType.WORKFLOW
    sort_contract = SORT_CONTRACTS[EntityType.WORKFLOW]
    id_column = DealWorkflow.id

    columns: dict[str, ColumnElement[Any]] = {
        "id": DealWorkflow.id,
        "deal_id": DealWorkflow.deal_id,
        "workflow_type": DealWorkflow.workflow_type,
        "stage": DealWorkflow.current_stage,
        "status": DealWorkflow.status,
        "organization_id": Deal.tenant_id.label("organization_id"),
        "deal_title": Deal.deal_number.label("deal_title"),
        "created_at": DealWorkflow.created_at,
        "updated_at": DealWorkflow.updated_at,
        "due_date": sla_min_due_date(),
    }

    search_fields: tuple[str, ...] = ("workflow_type", "stage", "status", "deal_title")

    @classmethod
    def default_specs(cls) -> tuple[QuerySpecification, ...]:
        return (NotDeletedSpec(DealWorkflow.deleted_at),)

    @classmethod
    def base_stmt(cls) -> Select:
        return (
            select(
                DealWorkflow.id.label("workflow_id"),
                DealWorkflow.deal_id.label("deal_id"),
                DealWorkflow.workflow_type.label("workflow_type"),
                DealWorkflow.current_stage.label("stage"),
                DealWorkflow.status.label("status"),
                DealWorkflow.started_at.label("started_at"),
                DealWorkflow.completed_at.label("completed_at"),
                DealWorkflow.created_at.label("created_at"),
                Deal.deal_number.label("deal_title"),
                Deal.tenant_id.label("organization_id"),
            )
            .outerjoin(Deal, Deal.id == DealWorkflow.deal_id)
        )

    @classmethod
    def to_item(cls, row: Any) -> SearchItem:
        return SearchItem(
            entity_type=EntityType.WORKFLOW,
            entity_id=str(row.workflow_id),
            title=row.deal_title or f"{row.workflow_type} · {row.stage}",
            data={
                "workflow_id": str(row.workflow_id),
                "deal_id": _uuid(row.deal_id),
                "deal_title": row.deal_title,
                "workflow_type": row.workflow_type,
                "stage": row.stage,
                "status": row.status,
                "started_at": _iso(row.started_at),
                "completed_at": _iso(row.completed_at),
                "created_at": _iso(row.created_at),
                "organization_id": _uuid(row.organization_id),
                "checkpoints": {"total": 0, "completed": 0},  # _enrich
                "sla": None,  # _enrich: {"due_date", "status"}
            },
        )


# ═══════════════════════════════════════════════════════════════════
# Сериализация значений
# ═══════════════════════════════════════════════════════════════════


def _iso(value: Any) -> str | None:
    """datetime/date → ISO-строка; None → None; str → как есть."""
    if value is None:
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def _uuid(value: Any) -> str | None:
    """UUID → str; None → None."""
    if value is None:
        return None
    return str(value)


def _num(value: Any) -> float | int | None:
    """Decimal/float/int → число; None → None."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return float(value)
    return value
