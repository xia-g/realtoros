"""SQLAlchemy ORM model for compliance.organization_profiles.

Mapping between the database and domain model.
Conversion happens in repository.py (_to_domain / _from_domain).
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, JSON, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base


class OrganizationProfileTable(Base):
    """SQLAlchemy ORM model for compliance.organization_profiles.

    Использует schema='compliance' — Product Layer, не Platform schema.
    """

    __tablename__ = "organization_profiles"
    __table_args__ = {"schema": "compliance", "extend_existing": True}

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        primary_key=True,
        default=uuid.uuid4,
    )
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(20), nullable=False)
    inn: Mapped[str] = mapped_column(String(12), nullable=False, unique=True)
    tax_regime: Mapped[str] = mapped_column(String(30), nullable=False)
    has_employees: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    has_vat: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    region_code: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    region_system: Mapped[str] = mapped_column(String(20), nullable=False, default="okato")
    reporting_period: Mapped[str] = mapped_column(
        String(20), nullable=False, default="yearly"
    )
    settings: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    created_by: Mapped[str | None] = mapped_column(String(100), nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(100), nullable=True)
    source: Mapped[str | None] = mapped_column(String(50), nullable=True)
    archived_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True
    )
