"""Pydantic request/response models for the Organization Profile API.

Request models — ввод от клиента (валидация Pydantic).
Response models — вывод клиенту (сериализация).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from compliance.domain.enums import (
    EntityType,
    OrganizationStatus,
    RegionSystem,
    ReportingPeriod,
    TaxRegime,
)


# ── Request Schemas ─────────────────────────────────────────────


class CreateOrganizationRequest(BaseModel):
    """POST /api/v1/organizations — request body."""

    organization_id: UUID | None = None
    name: str = Field(..., min_length=1, max_length=500)
    entity_type: EntityType
    inn: str = Field(..., min_length=10, max_length=12, pattern=r"^\d+$")
    tax_regime: TaxRegime
    has_employees: bool = False
    has_vat: bool = False
    region_code: str = ""
    region_system: RegionSystem = RegionSystem.OKATO
    reporting_period: ReportingPeriod = ReportingPeriod.YEARLY
    settings: dict[str, Any] = Field(default_factory=dict)
    created_by: str = ""
    source: str = "api"


class UpdateOrganizationRequest(BaseModel):
    """PUT /api/v1/organizations/{id} — request body.

    Все поля опциональны — partial update.
    """

    name: str | None = Field(None, min_length=1, max_length=500)
    entity_type: EntityType | None = None
    inn: str | None = Field(None, min_length=10, max_length=12, pattern=r"^\d+$")
    tax_regime: TaxRegime | None = None
    has_employees: bool | None = None
    has_vat: bool | None = None
    region_code: str | None = None
    region_system: RegionSystem | None = None
    reporting_period: ReportingPeriod | None = None
    settings: dict[str, Any] | None = None
    updated_by: str = ""


# ── Response Schemas ────────────────────────────────────────────


class OrganizationResponse(BaseModel):
    """Single organization profile — response body."""

    organization_id: UUID
    name: str
    entity_type: EntityType
    inn: str
    tax_regime: TaxRegime
    has_employees: bool
    has_vat: bool
    region_code: str
    region_system: RegionSystem
    reporting_period: ReportingPeriod
    settings: dict[str, Any]
    version: int
    status: OrganizationStatus
    archived_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    created_by: str
    updated_by: str
    source: str

    class Config:
        from_attributes = True


class ListOrganizationsResponse(BaseModel):
    """GET /api/v1/organizations — list response.

    Возвращает список + метаданные пагинации.
    """

    organizations: list[OrganizationResponse]
    total: int
    limit: int
    offset: int


# ── Error Schemas ───────────────────────────────────────────────


class ErrorResponse(BaseModel):
    """Standard error response with machine-readable code."""

    detail: str
    code: str = "error"
