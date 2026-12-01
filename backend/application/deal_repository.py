"""Deal Repository with Specification pattern.

B4 Phase 3: Provides repository interface and SQLAlchemy implementation
for Deal queries. Specifications encapsulate filter/search criteria.
No raw SQL in API routes — all queries go through repository.

Design:
  - DealRepository (ABC): interface contract
  - DealSpecification (ABC): composable filter specifications
  - SQLAlchemyDealRepository: concrete implementation
  - SearchSpec, StatusSpec, etc.: concrete filter specs

Freeze v2 I7: Repository pattern ensures business logic is separated from
persistence. Application Service → Repository, never raw SQL in routes.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date
from typing import Any
from uuid import UUID

from sqlalchemy import Select, select, func, or_
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.deal import Deal


# ═══════════════════════════════════════════════════════════════════
# Specification pattern
# ═══════════════════════════════════════════════════════════════════


class DealSpecification(ABC):
    """Base specification for Deal queries.

    Each concrete spec adds WHERE clauses to a SQLAlchemy Select statement.
    Specs are composable — apply() modifies the query in place.
    """

    @abstractmethod
    def apply(self, stmt: Select) -> Select:
        """Apply this specification to the given select statement."""
        ...


class StatusSpec(DealSpecification):
    """Filter by deal stage (canonical ``app.deals.deal_stage``)."""

    def __init__(self, status: str) -> None:
        self._status = status

    def apply(self, stmt: Select) -> Select:
        return stmt.where(Deal.deal_stage == self._status)


class LifecycleStageSpec(DealSpecification):
    """Filter by lifecycle stage (maps to canonical ``deal_stage``)."""

    def __init__(self, stage: str) -> None:
        self._stage = stage

    def apply(self, stmt: Select) -> Select:
        return stmt.where(Deal.deal_stage == self._stage)


class DealTypeSpec(DealSpecification):
    """Filter by deal type (canonical ``deal_type`` is not a column; no-op pass-through).

    Canonical ``app.deals`` carries ``deal_stage`` rather than a separate type.
    Kept for API contract compatibility; matches all rows.
    """

    def __init__(self, deal_type: str) -> None:
        self._deal_type = deal_type

    def apply(self, stmt: Select) -> Select:
        return stmt


class OrganizationIdSpec(DealSpecification):
    """Filter by organization (canonical ``app.deals.tenant_id``)."""

    def __init__(self, organization_id: str) -> None:
        self._organization_id = organization_id

    def apply(self, stmt: Select) -> Select:
        return stmt.where(Deal.tenant_id == self._organization_id)


class TenantSpec(DealSpecification):
    """Mandatory server-side tenant predicate (canonical ``app.deals.tenant_id``).

    ``OrganizationIdSpec`` echoes a client filter; this spec is always applied
    from the trusted request context, so a privileged connection cannot list
    another tenant's deals.
    """

    def __init__(self, tenant_id: UUID) -> None:
        self._tenant_id = tenant_id

    def apply(self, stmt: Select) -> Select:
        return stmt.where(Deal.tenant_id == self._tenant_id)


class PropertyIdSpec(DealSpecification):
    """Filter by property_id."""

    def __init__(self, property_id: str) -> None:
        self._property_id = property_id

    def apply(self, stmt: Select) -> Select:
        return stmt.where(Deal.property_id == self._property_id)


class DateRangeSpec(DealSpecification):
    """Filter by created_at date range.

    Supports:
      - date_from only: created_at >= date_from
      - date_to only: created_at <= date_to (end of day)
      - both: created_at BETWEEN
    """

    def __init__(self, date_from: date | None = None, date_to: date | None = None) -> None:
        self._date_from = date_from
        self._date_to = date_to

    def apply(self, stmt: Select) -> Select:
        from datetime import datetime, time

        if self._date_from:
            start_dt = datetime.combine(self._date_from, time.min)
            stmt = stmt.where(Deal.created_at >= start_dt)
        if self._date_to:
            end_dt = datetime.combine(self._date_to, time.max)
            stmt = stmt.where(Deal.created_at <= end_dt)
        return stmt


class SearchSpec(DealSpecification):
    """Full-text-like search across deal fields.

    Searches:
      - Deal title (ILIKE)
      - Deal description (ILIKE)
      - Deal source (ILIKE — can contain contract number/cadastral info)

    For deep search (address, cadastral, client name), the repository
    may extend this via JOINs. Currently uses ILIKE for PostgreSQL.
    """

    def __init__(self, query: str) -> None:
        self._query = query

    def apply(self, stmt: Select) -> Select:
        pattern = f"%{self._query}%"
        return stmt.where(
            or_(
                Deal.deal_number.ilike(pattern),
                Deal.cancellation_reason.ilike(pattern),
            )
        )


class NotDeletedSpec(DealSpecification):
    """Exclude soft-deleted deals."""

    def apply(self, stmt: Select) -> Select:
        return stmt.where(Deal.deleted_at.is_(None))


# ═══════════════════════════════════════════════════════════════════
# Filter DTO — combines all filter fields into a single object
# ═══════════════════════════════════════════════════════════════════


@dataclass
class DealFilterParams:
    """All supported deal filter parameters.

    Used by DealApplicationService.list_deals() to build a list of
    DealSpecifications for the repository query.
    """

    status: str | None = None
    lifecycle_stage: str | None = None
    deal_type: str | None = None
    organization_id: str | None = None
    property_id: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    search: str | None = None

    # Pagination
    page: int = 1
    page_size: int = 50

    # Sorting
    sort_by: str = "created_at"
    sort_desc: bool = True

    def to_specs(self) -> list[DealSpecification]:
        """Convert filter params to a list of specifications."""
        specs: list[DealSpecification] = [NotDeletedSpec()]

        if self.status:
            specs.append(StatusSpec(self.status))
        if self.lifecycle_stage:
            specs.append(LifecycleStageSpec(self.lifecycle_stage))
        if self.deal_type:
            specs.append(DealTypeSpec(self.deal_type))
        if self.organization_id:
            specs.append(OrganizationIdSpec(self.organization_id))
        if self.property_id:
            specs.append(PropertyIdSpec(self.property_id))
        if self.date_from or self.date_to:
            specs.append(DateRangeSpec(self.date_from, self.date_to))
        if self.search and self.search.strip():
            specs.append(SearchSpec(self.search.strip()))

        return specs


# ═══════════════════════════════════════════════════════════════════
# Repository Interface
# ═══════════════════════════════════════════════════════════════════


@dataclass
class PaginatedResult:
    """Generic paginated result container."""

    items: list[dict[str, Any]]
    total: int
    limit: int
    offset: int


class DealRepository(ABC):
    """Repository interface for Deal queries.

    Contract: all methods accept a SQLAlchemy session.
    Implementation handles the actual query construction.
    No raw SQL in API or Application Service layers.
    """

    @abstractmethod
    async def find_by_id(
        self, session: AsyncSession, deal_id: UUID, tenant_id: UUID
    ) -> dict[str, Any] | None:
        """Find a deal by its UUID within one tenant. Returns None if not found."""
        ...

    @abstractmethod
    async def find_entity_by_id(
        self, session: AsyncSession, deal_id: UUID, tenant_id: UUID
    ) -> Any | None:
        """Load the ORM entity scoped to one tenant; None when absent or foreign."""
        ...

    @abstractmethod
    async def find_all(
        self,
        session: AsyncSession,
        specs: list[DealSpecification],
        *,
        limit: int = 50,
        offset: int = 0,
        sort_by: str = "created_at",
        sort_desc: bool = True,
    ) -> PaginatedResult:
        """Find deals matching all given specifications, with pagination.

        Returns:
            PaginatedResult with items (list of dicts), total count, limit, offset.
        """
        ...


# ═══════════════════════════════════════════════════════════════════
# SQLAlchemy Implementation
# ═══════════════════════════════════════════════════════════════════


class SQLAlchemyDealRepository(DealRepository):
    """SQLAlchemy implementation of DealRepository.

    Uses the Deal ORM model for all queries. Only this class contains
    actual SQL generation logic — Application Services delegate to it.
    """

    async def find_by_id(
        self, session: AsyncSession, deal_id: UUID, tenant_id: UUID
    ) -> dict[str, Any] | None:
        """Find a single deal by ID inside one tenant.

        The tenant predicate is explicit so isolation holds even when the
        connection is privileged and RLS is bypassed.

        Returns a dict of column values (keyed by column name),
        or None if the deal doesn't exist, belongs to another tenant,
        or is soft-deleted.
        """
        stmt = (
            select(Deal)
            .where(Deal.id == deal_id)
            .where(Deal.tenant_id == tenant_id)
            .where(Deal.deleted_at.is_(None))
        )
        result = await session.execute(stmt)
        deal = result.scalar_one_or_none()
        if deal is None:
            return None
        return _deal_to_dict(deal)

    async def find_entity_by_id(
        self, session: AsyncSession, deal_id: UUID, tenant_id: UUID
    ) -> Any | None:
        """Load the ORM entity inside one tenant.

        Same explicit tenant predicate as ``find_by_id``: a row of another
        tenant is indistinguishable from a missing one even on a privileged
        connection.
        """
        stmt = (
            select(Deal)
            .where(Deal.id == deal_id)
            .where(Deal.tenant_id == tenant_id)
            .where(Deal.deleted_at.is_(None))
        )
        result = await session.execute(stmt)
        return result.scalar_one_or_none()

    async def find_all(
        self,
        session: AsyncSession,
        specs: list[DealSpecification],
        *,
        limit: int = 50,
        offset: int = 0,
        sort_by: str = "created_at",
        sort_desc: bool = True,
    ) -> PaginatedResult:
        """Find deals matching specifications, with pagination and count.

        Two-pass query: first COUNT, then SELECT.
        Uses SQLAlchemy ORM (not raw SQL) for all query construction.
        """
        # Base query — apply all specs to build WHERE
        base = select(Deal)
        for spec in specs:
            base = spec.apply(base)

        # Count total matching rows
        count_stmt = select(func.count()).select_from(base.subquery())
        count_result = await session.execute(count_stmt)
        total = count_result.scalar_one()

        # Apply sorting
        sort_col = getattr(Deal, sort_by, Deal.created_at)
        if sort_desc:
            base = base.order_by(sort_col.desc())
        else:
            base = base.order_by(sort_col.asc())

        # Apply pagination
        base = base.limit(limit).offset(offset)

        result = await session.execute(base)
        deals = result.scalars().all()

        return PaginatedResult(
            items=[_deal_to_dict(d) for d in deals],
            total=total,
            limit=limit,
            offset=offset,
        )


# ═══════════════════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════════════════


def _deal_to_dict(deal: Deal) -> dict[str, Any]:
    """Convert a Deal ORM instance to a plain dict for DTO construction.

    Explicit column mapping ensures all fields are present in the dict.
    """
    return {
        "id": str(deal.id),
        "deal_number": deal.deal_number,
        "tenant_id": str(deal.tenant_id),
        "deal_stage": deal.deal_stage,
        "property_id": str(deal.property_id),
        "lead_agent_id": str(deal.lead_agent_id),
        "transaction_price": deal.transaction_price,
        "deposit_amount": deal.deposit_amount,
        "commission_expected": deal.commission_expected,
        "commission_agreed": deal.commission_agreed,
        "target_closing_date": deal.target_closing_date,
        "actual_closing_date": deal.actual_closing_date,
        "cancellation_reason": deal.cancellation_reason,
        "version": deal.version,
        "created_at": deal.created_at,
        "created_by": str(deal.created_by) if deal.created_by else None,
        "updated_at": deal.updated_at,
        "updated_by": str(deal.updated_by) if deal.updated_by else None,
        "deleted_at": deal.deleted_at,
    }
