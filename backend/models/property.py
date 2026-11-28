from __future__ import annotations

from datetime import datetime
import uuid

from sqlalchemy import DateTime, ForeignKey, Integer, Numeric, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.database import Base
from backend.models.base import UUIDMixin, TimestampMixin


class Property(UUIDMixin, TimestampMixin, Base):
    """Property — aligned to canonical ``app.properties`` schema.

    Columns match the canonical bootstrap DDL exactly:
      property_id, tenant_id, cadastral_number, property_type, status,
      address_raw, address_fias_id, address_parsed, total_area, living_area,
      kitchen_area, floor, floors_total, build_year, version, created_at,
      created_by, updated_at, updated_by, deleted_at.

    Ownership is modelled by ``app.property_rights`` (owner_name + share),
    not by a client FK on the property itself.
    """

    __tablename__ = "properties"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        name="property_id",
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.tenant_id"), nullable=False
    )
    cadastral_number: Mapped[str | None] = mapped_column(String(50), nullable=True)
    property_type: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="DRAFT", nullable=False)
    address_raw: Mapped[str | None] = mapped_column(Text, nullable=True)
    address_fias_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    address_parsed: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    total_area: Mapped[float | None] = mapped_column(Numeric(12, 2), nullable=True)
    living_area: Mapped[float | None] = mapped_column(Numeric(12, 2), nullable=True)
    kitchen_area: Mapped[float | None] = mapped_column(Numeric(12, 2), nullable=True)
    floor: Mapped[int | None] = mapped_column(Integer, nullable=True)
    floors_total: Mapped[int | None] = mapped_column(Integer, nullable=True)
    build_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    version: Mapped[int] = mapped_column(default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=datetime.utcnow,
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.user_id"), nullable=True, default=None
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=datetime.utcnow,
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.user_id"), nullable=True, default=None
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )

    deals: Mapped[list["Deal"]] = relationship(
        "Deal", back_populates="property",
        primaryjoin="foreign(Deal.property_id) == remote(Property.id)",
    )  # noqa: F821
    property_documents: Mapped[list["Document"]] = relationship(
        "Document", back_populates="property",
        primaryjoin="foreign(Document.property_id) == remote(Property.id)",
    )  # noqa: F821
    property_tasks: Mapped[list["Task"]] = relationship(
        "Task", back_populates="property",
        primaryjoin="foreign(Task.property_id) == remote(Property.id)",
    )  # noqa: F821
