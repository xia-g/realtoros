"""Organization — aligned to canonical ``app.organizations`` schema (Package C / C10, S7.01).

Columns match the canonical bootstrap DDL exactly:
  organization_id, tenant_id, name, legal_name, inn, kpp, ogrn,
  legal_form, tax_regime_type, legal_address, is_active, version,
  created_at, created_by, updated_at, updated_by, deleted_at.
"""

from __future__ import annotations

from datetime import datetime
import uuid

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base
from backend.models.base import TimestampMixin, UUIDMixin


class Organization(UUIDMixin, TimestampMixin, Base):
    """Organization aggregate row mapped to canonical ``app.organizations`` (S7.01)."""

    __tablename__ = "organizations"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        name="organization_id",
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("public.tenants.tenant_id"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    legal_name: Mapped[str] = mapped_column(String(255), nullable=False)
    inn: Mapped[str] = mapped_column(String(12), nullable=False)
    kpp: Mapped[str | None] = mapped_column(String(9), nullable=True)
    ogrn: Mapped[str | None] = mapped_column(String(15), nullable=True)
    legal_form: Mapped[str] = mapped_column(String(32), nullable=False)
    tax_regime_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="USN_INCOME"
    )
    legal_address: Mapped[dict] = mapped_column(JSONB, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=datetime.utcnow
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("public.users.user_id"), nullable=True, default=None
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=datetime.utcnow
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("public.users.user_id"), nullable=True, default=None
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )
