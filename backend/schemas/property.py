from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class PropertyCreate(BaseModel):
    tenant_id: UUID | None = None
    cadastral_number: str | None = None
    address_raw: str = Field(..., min_length=1)
    address_fias_id: UUID | None = None
    address_parsed: dict = Field(default_factory=dict)
    property_type: str = "APARTMENT"
    status: str = "DRAFT"
    total_area: float = Field(..., ge=0)
    living_area: float | None = Field(None, ge=0)
    kitchen_area: float | None = Field(None, ge=0)
    floor: int | None = Field(None, ge=0)
    floors_total: int | None = Field(None, ge=0)
    build_year: int | None = Field(None, ge=0)
    created_by: UUID | None = None


class PropertyUpdate(BaseModel):
    cadastral_number: str | None = None
    address_raw: str | None = None
    address_fias_id: UUID | None = None
    address_parsed: dict | None = None
    property_type: str | None = None
    status: str | None = None
    total_area: float | None = Field(None, ge=0)
    living_area: float | None = Field(None, ge=0)
    kitchen_area: float | None = Field(None, ge=0)
    floor: int | None = Field(None, ge=0)
    floors_total: int | None = Field(None, ge=0)
    build_year: int | None = Field(None, ge=0)


class PropertyResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    tenant_id: UUID | None = None
    cadastral_number: str | None = None
    address_raw: str
    address_parsed: dict = Field(default_factory=dict)
    property_type: str
    status: str
    total_area: float
    living_area: float | None = None
    kitchen_area: float | None = None
    floor: int | None = None
    floors_total: int | None = None
    build_year: int | None = None
    version: int = 1
    created_by: UUID | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
